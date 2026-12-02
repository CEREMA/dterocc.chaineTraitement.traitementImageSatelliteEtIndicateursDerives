#! /usr/bin/python
# -*- coding: utf-8 -*-

#############################################################################
# Copyright (©) CEREMA/DTerOCC/DT/OSECC  All rights reserved.               #
#############################################################################

#############################################################################
#                                                                           #
# FONCTIONS DE EVOLUEES SUR LES VECTEURS (Traitement en GeoPandas)          #
#                                                                           #
#############################################################################


from __future__ import print_function
import sys,os,glob

import pandas as pd
import geopandas as gpd
import numpy as np
from shapely.geometry import MultiLineString, LineString, MultiPolygon, Polygon, box, GeometryCollection, Point
from shapely.strtree import STRtree
from shapely.ops import unary_union, split, linemerge
from shapely.validation import make_valid
from joblib import Parallel, delayed
import shapely

from Lib_operator import *
from Lib_log import timeLine
from Lib_display import bold,black,red,green,yellow,blue,magenta,cyan,endC
from Lib_file import renameVectorFile, removeVectorFile, removeFile

# debug = 0 : affichage minimum de commentaires lors de l'execution du script
# debug = 3 : affichage maximum de commentaires lors de l'execution du script. Intermédiaire : affichage intermédiaire
debug = 2

###########################################################################################################################################
# FONCTIONS INTERNES                                                                                                                      #
###########################################################################################################################################

########################################################################
# FONCTION reduce_line()                                               #
########################################################################
def reduce_line(line, length):
    """
    # ROLE: Réduire l'extrémité d'une ligne.
    """
    if not isinstance(line, LineString):
        raise TypeError(cyan + "reduce_line() : " + bold + red +"Expected a LineString geometry" + endC)

    # Vérifier si la ligne a au moins deux points
    if len(line.coords) < 2:
        return line

    # Définition des points de départ et d'arrivée
    start_point = line.coords[0]
    end_point = line.coords[-1]

    # Calculer les différences de coordonnées (direction de la ligne)
    dx_start = line.coords[1][0] - start_point[0]
    dy_start = line.coords[1][1] - start_point[1]
    dx_end = end_point[0] - line.coords[-2][0]
    dy_end = end_point[1] - line.coords[-2][1]

    # Calcul de la longueur des segments de départ et de fin
    start_length = (dx_start**2 + dy_start**2)**0.5
    end_length = (dx_end**2 + dy_end**2)**0.5

    # Vérifier si la ligne est trop courte pour être réduite
    total_length = line.length
    if total_length <= 2 * length:
        return LineString([line.interpolate(length), line.interpolate(total_length - length)])

    # Éviter la division par zéro
    if start_length == 0 or end_length == 0:
        return line

    # Calcul des nouveaux points raccourcis
    new_start = (start_point[0] + (dx_start / start_length) * length,
                 start_point[1] + (dy_start / start_length) * length)
    new_end = (end_point[0] - (dx_end / end_length) * length,
               end_point[1] - (dy_end / end_length) * length)

    # Création de la nouvelle ligne
    new_coords = [new_start] + list(line.coords[1:-1]) + [new_end]

    try:
        new_coords = [(x, y) for x, y, *rest in new_coords]  # Suppression des altitudes si présentes
        reduced_line = LineString(new_coords)
    except ValueError as e:
        print(cyan + "reduce_line() : " + bold + red + f"Failed to create LineString: {e}" + endC)
        return line

    return reduced_line

########################################################################
# FONCTION reduce_multiline()                                          #
########################################################################
def reduce_multiline(multiline, length):
    """
    # ROLE: Réduire l'extrémité de toutes les multilignes.
    """
    if not isinstance(multiline, MultiLineString):
        return multiline  # Retourner tel quel si ce n'est pas un MultiLineString
    reduced_lines = [reduce_line(line, length) for line in multiline.geoms]
    return MultiLineString(reduced_lines)

########################################################################
# FONCTION process_reduction_lines()                                   #
########################################################################
def process_reduction_lines(geom, reduction_length):
    """
    # ROLE: Réduire l'extrémité de toutes les géomtries lignes ou multilignes.
    """
    if isinstance(geom, LineString):
        return reduce_line(geom, reduction_length)
    elif isinstance(geom, MultiLineString):
        return reduce_multiline(geom, reduction_length)
    return geom  # Retourne tel quel si ce n'est ni une ligne ni une multi-ligne

########################################################################
# FONCTION extend_line()                                               #
########################################################################
def extend_line(line, length):
    """
    # ROLE: Étend une ligne de type LineString en ajoutant un segment à ses extrémités.
    """
    if not isinstance(line, LineString):
        raise TypeError(cyan + "extend_line() : " + bold + red + "Expected a LineString geometry" + endC)

    start_point = line.coords[0]
    end_point = line.coords[-1]

    if len(line.coords) > 1:
        dx_start = line.coords[1][0] - start_point[0]
        dy_start = line.coords[1][1] - start_point[1]
        dx_end = end_point[0] - line.coords[-2][0]
        dy_end = end_point[1] - line.coords[-2][1]
    else:
        dx_start = dy_start = dx_end = dy_end = 0

    start_length = (dx_start**2 + dy_start**2)**0.5
    end_length = (dx_end**2 + dy_end**2)**0.5

    if start_length == 0 or end_length == 0:
        return line

    new_start = (start_point[0] - (dx_start / start_length) * length,
                 start_point[1] - (dy_start / start_length) * length)
    new_end = (end_point[0] + (dx_end / end_length) * length,
               end_point[1] + (dy_end / end_length) * length)

    new_coords = [new_start] + list(line.coords[1:-1]) + [new_end]

    try:
        new_coords = [(x, y) for x, y, *rest in new_coords]
        extended_line = LineString(new_coords)
    except ValueError as e:
        print(cyan + "extend_line() : " + bold + red + f"Failed to create LineString: {e}" + endC)
        return line

    return extended_line

########################################################################
# FONCTION extract_extension_part()                                    #
########################################################################
def extract_extension_part(extended_line, original_line, buffer_size=1e-9):
    """
    # ROLE: Renvoie uniquement les parties nouvellement ajoutées de la ligne étendue.
    """
    if not isinstance(original_line, LineString) or not isinstance(extended_line, LineString):
        return None

    # Étendre légèrement original_line avec un buffer pour éviter les résidus
    buffered_original = original_line.buffer(buffer_size)

    # Soustraire avec la version légèrement étendue
    extension_part = extended_line.difference(buffered_original)

    # Si l'extension reste vide après soustraction, retourner None
    if extension_part.is_empty:
        return None

    # Gérer le cas où on obtient plusieurs segments
    if isinstance(extension_part, MultiLineString):
        # Supprimer toute portion touchant encore l'original (vérification finale)
        filtered_parts = [line for line in extension_part.geoms if not line.intersects(original_line)]
        return MultiLineString(filtered_parts) if filtered_parts else None

    # Vérifier si l'extension restante touche encore `original_line`
    if extension_part.intersects(original_line):
        return None

    return extension_part

########################################################################
# FONCTION check_intersection_with_reference()                         #
########################################################################
def check_intersection_with_reference(extension_part, reference_lines, reference_index):
    """
    # ROLE: Vérifiez si la partie d'extension croise l'une des lignes de références.
    """
    if extension_part is None:
        return False

    bounding_box = box(*extension_part.bounds)
    possible_indices = reference_index.query(bounding_box)

    for idx in possible_indices:
        reference_line = reference_lines[idx]
        if isinstance(reference_line, (LineString, MultiLineString)):
            if extension_part.intersects(reference_line):
                return True

    return False

########################################################################
# FONCTION process_extension()                                         #
########################################################################
def process_extension(extension, segment_line, is_cut_extension, reference_lines, reference_index):
    """
    # ROLE: Traite une extension en la coupant avec les lignes de référence et en gardant le segment le plus proche.
    """
    if extension is None or not check_intersection_with_reference(extension, reference_lines, reference_index):
        return []

    if not is_cut_extension :
        return [extension]

    reference_union = unary_union(reference_lines)
    if extension.intersects(reference_union):
        extension_cut = extension.difference(reference_union)
    else:
        extension_cut = extension

    extension_split = split(extension_cut, reference_union)

    # Sélectionner le segment le plus proche
    if isinstance(extension_split, GeometryCollection):
        closest_segment = min(extension_split.geoms, key=lambda seg: seg.distance(segment_line))
    else:
        closest_segment = extension

    # Retourner les segments sous forme de liste
    if isinstance(closest_segment, MultiLineString):
        return list(closest_segment.geoms)
    else:
        return [closest_segment]

########################################################################
# FONCTION process_extend_segment()                                    #
########################################################################
def process_extend_segment(segment_line, length, is_cut_extension, reference_lines, reference_index):
    """
    # ROLE: Étend un segment et traite ses extensions.
    """
    extended_line = extend_line(segment_line, length)
    extension_part = extract_extension_part(extended_line, segment_line)

    segments_line_list = [segment_line]  # Toujours conserver le segment original

    if isinstance(extension_part, LineString):
        segments_line_list.extend(process_extension(extension_part, segment_line, is_cut_extension, reference_lines, reference_index))

    elif isinstance(extension_part, MultiLineString):
        for extension in extension_part.geoms:
            segments_line_list.extend(process_extension(extension, segment_line, is_cut_extension, reference_lines, reference_index))

    return segments_line_list

########################################################################
# FONCTION apply_extend_line_and_check_intersection()                  #
########################################################################
def apply_extend_line_and_check_intersection(segment_line, length, is_cut_extension, reference_lines, reference_index):
    """
    # ROLE: Applique l'extension aux segments, gère les intersections et retourne les nouvelles géométries.
    """
    if isinstance(segment_line, LineString):
        result_segments = process_extend_segment(segment_line, length, is_cut_extension, reference_lines, reference_index)
        return MultiLineString(result_segments)

    elif isinstance(segment_line, MultiLineString):
        extended_lines_list = []
        for line in segment_line.geoms:
            extended_lines_list.extend(process_extend_segment(line, length, is_cut_extension, reference_lines, reference_index))

        if extended_lines_list:
            return unary_union(extended_lines_list)  # Fusionner toutes les lignes étendues
        else:
            return segment_line

    return segment_line  # Si ce n'est ni LineString ni MultiLineString, on retour

###########################################################################################################################################
# FONCTIONS EXTERNES                                                                                                                      #
###########################################################################################################################################

########################################################################
# FONCTION isVectorFileEmpty()                                         #
########################################################################
def isVectorFileEmpty(filepath, layer=None):
    """
    # ROLE:
    #   Teste si un fichier vecteur est vide.
    #
    # PARAMETERS:
    #     filepath (str): fichier vecteur à tester.
    #     layer (str): nom de la couche.
    # RETURNS:
    #     None
    """
    try:
        gdf = gpd.read_file(filepath, layer=layer) if layer else gpd.read_file(filepath)

        # Vérifie s'il y a au moins une ligne ET que la géométrie n'est pas nulle
        print()
        return gdf.empty or gdf['geometry'].isna().all()
    except Exception as e:
        print(cyan + "isVectorFileEmpty() : " + bold + yellow + f"Erreur lors de la lecture du fichier : {e}" + endC)
        return True  # On considère qu’il est vide si on ne peut pas le lire

########################################################################
# FUNCTION explodeMultiGdf()                                           #
########################################################################
def explodeMultiGdf(gdf, field_fid):
    """
    # ROLE:
    #     Transforme des géométries multiple en géométries simple.
    #
    # PARAMETERS:
    #     gdf : descripteur sur les multi géométries à transormer.
    #     field_fid :  nom du champs contenat l'id.
    # RETURNS:
    #     une GeoDataFrame sur les géométries transormés
    """

    new_geometries = []
    new_data = []  # List to store data from input DataFrame

    index = 0
    for _, row in gdf.iterrows():
        geometry = row['geometry']
          # Dictionary to store data from the input row

        if geometry.geom_type == 'Polygon' or geometry.geom_type == 'LineString':
            new_geometries.append(geometry)
            row[field_fid] = index
            data = {}
            data.update(row.drop('geometry'))  # Add non-geometry fields to data
            new_data.append(data)
            index += 1
        elif geometry.geom_type == 'MultiPolygon' or geometry.geom_type == 'MultiLineString':
            for poly in geometry.geoms:
                new_geometries.append(poly)
                new_row = row.copy()
                new_row[field_fid] = index
                data = {}
                data.update(new_row.drop('geometry'))  # Add non-geometry fields to data
                new_data.append(data)
                index += 1

    # Create a GeoDataFrame from new_data and new_geometries
    return gpd.GeoDataFrame(new_data, geometry=new_geometries, crs=gdf.crs)

########################################################################
# FONCTION getContainmentIndex()                                       #
########################################################################
def getContainmentIndex(gdf):
    """
    # ROLE:
    #     Définie les polygones intérieurs.
    #
    # PARAMETERS:
    #     gdf : descripteur sur les géométries à modifiées.
    # RETURNS:
    #     une GeoDataFrame sur les géométries transormés
    """

    gdf = gdf.copy()
    gdf['contain_idx'] = gdf.index  # Par défaut, chaque polygone s'appartient à lui-même

    spatial_index = gdf.sindex

    for idx_inner, inner_row in gdf.iterrows():
        inner_geom = inner_row.geometry
        buffered_inner_geom = inner_geom.buffer(0.001)

        # Récupération robuste de tous les sommets extérieurs du polygone ou multipolygone
        inner_coords = []
        if isinstance(inner_geom, Polygon):
            inner_coords.extend(list(inner_geom.exterior.coords))
        elif isinstance(inner_geom, MultiPolygon):
            for part in inner_geom.geoms:
                inner_coords.extend(list(part.exterior.coords))
        else:
            continue  # On ignore les géométries non prises en charge

        # Recherche des polygones potentiellement contenant
        possible_matches_index = list(spatial_index.intersection(buffered_inner_geom.bounds))

        for idx in possible_matches_index:
            if idx != idx_inner:
                polygon = gdf.loc[idx, 'geometry']

                # Vérification : tous les points du polygone sont-ils couverts ?
                if all(polygon.covers(Point(x, y)) for x, y in inner_coords):
                    gdf.at[idx_inner, 'contain_idx'] = idx
                    break

    return gdf

########################################################################
# FONCTION extendLines()                                               #
########################################################################
def extendLines(vector_input, vector_output, vector_ref_input="", extension_length_lines=10, is_cut_extension=True, epsg=2154, format_vector='ESRI Shapefile'):
    """
    # Rôle : cette fonction permet d'etendre les extrémitées de lignes.
    # Paramètres en entrée :
    #       vector_input : vecteur d'entrée lignes, celui à qui on veut etendre les extrémitées des lignes
    #       vector_output : vecteur de sortie, resultat du traitement vector_input + les extensions de lignes jusqu'au croisement de lignes
    #       vector_ref_input : vecteur d'entrée lignes, celui à qui sert pour detecter le croisement et stoper l'extension
    #       extension_length_lines : valeur de l'extention des lignes maximales en mètres (par défaut : 10)
    #       is_cut_extension : boolean si demande de couper l'extension à l'intersection d'une autre lignes (par défaut : True)
    #       epsg : projection à appliquer, code EPSG (par défaut : 2154)
    #       format_vector : format du vecteur de sortie (par défaut : ESRI Shapefile)
    # Paramètres en sortie :
    #       N.A.
    """
    if debug >=2:
        print(cyan + "extendLines() : " + bold + green + "Extension des extrémitées de lignes du fichier vecteur : " + endC + vector_input)
        starting_event = "extendLines() : starting : "
        timeLine("", starting_event)

    # Les données d'entrées
    reduction_length = 0.1 # taille de la reduction des lignes de référence en metres

    # Cas ou vector_ref_input est vide
    if vector_ref_input == "" :
        vector_ref_input = vector_input

    # Charger les données
    gdf_lines = gpd.read_file(vector_input)
    gdf_reference = gpd.read_file(vector_ref_input)

    # Convertir MultiLineString en plusieurs LineString
    gdf_lines = gdf_lines.explode(index_parts=False)

    # Filtre pour ne garder que les lignes et munti-lignes
    gdf_reference_clean = gdf_reference[(gdf_reference["geometry"].geom_type == 'LineString') | (gdf_reference["geometry"].geom_type == 'MultiLineString')]

    # Filtrer les géométries invalides
    gdf_lines = gdf_lines[gdf_lines.is_valid]
    gdf_reference_clean = gdf_reference_clean[gdf_reference_clean.is_valid]

    # Reduire la ligne de reference pour la verification de connexion
    if vector_ref_input == vector_input :
        gdf_reference_clean["geometry"] = gdf_reference_clean["geometry"].apply(lambda geom: process_reduction_lines(geom, reduction_length))

    # Créer un spatial index pour les lignes de reference
    reference_lines = list(gdf_reference_clean['geometry'])
    reference_index = STRtree(reference_lines)

    # Appliquer l'extension à chaque ligne avec condition d'intersection en parallèle
    gdf_lines['geometry'] = Parallel(n_jobs=-1, backend='threading')(
        delayed(apply_extend_line_and_check_intersection)(geom, extension_length_lines, is_cut_extension, reference_lines, reference_index)
        for geom in gdf_lines['geometry'])

    # Sauvegarder le résultat
    #gdf_lines.to_file(vector_output, driver=format_vector, crs="EPSG:" + str(epsg))
    gdf_lines = gdf_lines.set_crs(epsg=epsg, inplace=False)
    gdf_lines.to_file(vector_output, driver=format_vector)

    if debug >=2:
        print(cyan + "extendLines() : " + bold + green + "Fin du traitement d'extension des lignes, résultat : " + endC + vector_output )
        ending_event = "extendLines() : Ending : "
        timeLine("", ending_event)
    return

###########################################################################################################################################
# FUNCTION removeRing()                                                                                                                   #
###########################################################################################################################################
def removeRing(geometry, area_threshold=500):
    """
    # ROLE:
    #     Fonction pour supprimer les anneaux (rings) d'une géométrie.
    #     Supprime les anneaux internes d'une géométrie si leur surface est inférieure à area_threshold.
    #
    # PARAMETERS:
    #     geometry : géometry polygone d'entrée.
    #     area_threshold (float): La surface maximale sous laquelle un anneau est supprimé.
    # RETURNS:
    #     La géométrie nettoyée sans ring (anneaux)
    """
    if geometry.geom_type == 'Polygon':
        # Filtrer les anneaux internes (interiors) selon la surface
        new_interiors = [
            ring for ring in geometry.interiors
            if Polygon(ring).area >= area_threshold
        ]
        return Polygon(geometry.exterior, new_interiors)

    elif geometry.geom_type == 'MultiPolygon':
        cleaned_polygons = [
            removeRing(poly, area_threshold) for poly in geometry.geoms
        ]
        return MultiPolygon(cleaned_polygons)

    else:
        # Ne rien faire si la géométrie n'est pas un polygone
        return geometry

########################################################################
# FONCTION cutPolygonSymetricDifference()                              #
########################################################################

########################################################################
# FUNCTION removeOverlaps()                                            #
########################################################################
def removeOverlaps(vector_input, vector_output, area_column='area', epsg=2154, format_vector='ESRI Shapefile'):
    """
    # ROLE:
    #   Suppression des superpositions de polygones
    #
    # PARAMETERS:
    #     vector_input (str): fichier vecteur d'entrée contenant des polygones qui se superpossent.
    #     vector_output (str): fichier vecteur de sortie nettoyés de superposition.
    #     area_column : nom de la colonne contenant la valeur de la surface du polygones (default : 'area').
    #     epsg (int): EPSG code of the desired projection (default is 2154).
    #     format_vector (str): Format for the output vector file (default is 'ESRI Shapefile').
    # RETURNS:
    #     None
    """
    # correct_geometry()
    def correct_geometry(geom):
        try:
            if not geom.is_valid or geom.is_empty:
                return make_valid(geom)
        except (TopologicalError, ValueError, AttributeError):
            return None
        return geom

    # Lire le fichier d'entrée
    crs = "EPSG:" + str(epsg)
    input_gdf = gpd.read_file(vector_input)
    new_geometries = []

    # Corriger les géométries invalides et les filtrer
    input_gdf['geometry'] = input_gdf['geometry'].apply(correct_geometry)
    input_gdf = input_gdf.dropna(subset=['geometry'])
    input_gdf = input_gdf[input_gdf.is_valid]

    # Calculer les surfaces des polygones et trier par surface
    input_gdf[area_column] = input_gdf['geometry'].area
    input_gdf = input_gdf.sort_values(by=area_column, ascending=False)

    # Fusionner les polygones pour éviter les chevauchements initiaux
    unified = unary_union(input_gdf['geometry'].tolist())
    i = 0
    for polygon in input_gdf['geometry']:
        if debug >= 1:
            print(cyan + "removeOverlaps() : " + endC + "polygone : " + str(i))
        i += 1
        if not polygon.is_valid:
            polygon = make_valid(polygon)  # Corriger les géométries invalides
        if unified.intersects(polygon):
            try:
                polygon = polygon.difference(unified)
                polygon = correct_geometry(polygon)
            except TopologicalError as e:
                print(f"TopologyException: {e}")
        if not polygon.is_empty:
            new_geometries.append(polygon)
            unified = unary_union(new_geometries)  # Mettre à jour la géométrie fusionnée

    # Créer un nouveau GeoDataFrame avec les géométries ajustées
    gdf_cleaned = gpd.GeoDataFrame(geometry=new_geometries, crs=input_gdf.crs)

    # Sauvegarde en fichier vecteur
    #gdf_cleaned.to_file(vector_output, crs=crs, driver=format_vector)
    gdf_cleaned = gdf_cleaned.set_crs(epsg=epsg, inplace=False)
    gdf_cleaned.to_file(vector_output, driver=format_vector)

    if debug >= 2:
        print(cyan + "removeOverlaps() : " + endC + "Fin des traitements suppression des superpositions des polygones nouveau fichier : " + vector_output)
    return

########################################################################
# FONCTION removeInteriorPolygons()                                    #
########################################################################
def removeInteriorPolygons(vector_input, vector_output, epsg=2154, format_vector='ESRI Shapefile'):

    """
    # ROLE:
    #   Suppression des polygonnes entierement contenus dans un autres polygones.
    #
    # PARAMETERS:
    #     vector_input (str): fichier vecteur d'entrée contenant des polygones qui se superpossent.
    #     vector_output (str): fichier vecteur de sortie nettoyés des polygones interieurs.
    #     epsg : EPSG code de projection
    #     format_vector (str): Format for the output vector file (default is 'ESRI Shapefile').
    # RETURNS:
    #     None
    """
    def merge_by_containment_index(gdf):
        """
        Fusionne les polygones contenus
        """
        return gdf.dissolve(by='contain_idx', as_index=False)

    if debug >=2:
        print(cyan + "removeInteriorPolygons() : " + bold + green + "Supression des polyones interieurs du fichier vecteur : " + endC + vector_input)
        starting_event = "removeInteriorPolygons() : starting : "
        timeLine("", starting_event)

    # Chargement
    gdf = gpd.read_file(vector_input)

    # Étape 1 : marquage des inclusions
    gdf_marked = getContainmentIndex(gdf)

    # Étape 2 : fusion par index
    gdf_merged = merge_by_containment_index(gdf_marked)

    # Export final
    del gdf_merged['contain_idx']
    #gdf_merged.to_file(vector_output, driver=format_vector, crs="EPSG:" + str(epsg))
    gdf_merged = gdf_merged.set_crs(epsg=epsg, inplace=False)
    gdf_merged.to_file(vector_output, driver=format_vector)

    if debug >=2:
        print(cyan + "removeInteriorPolygons() : " + bold + green + "Fin du traitement supression des polyones interieurs, résultat : " + endC + vector_output )
        ending_event = "removeInteriorPolygons() : Ending : "
        timeLine("", ending_event)

    return

########################################################################
# FUNCTION bufferPolylinesToPolygons()                                 #
########################################################################
def bufferPolylinesToPolygons(gdf, buffer_distance, field_buff, factor_buff, resolution=1, cap_style=2):
    """
    # ROLE:
    #     Convertie des polylignes en polygones avec une valeur de buffer contenu dans un champs ou avec une valeur fixe.
    #
    # PARAMETERS:
    #     gdf : descripteur vers les polylignes.
    #     buffer_distance : la valeur du buffer fixe None si field_buff != ""
    #     field_buff : le nom du champs contenant la valeur du buffer pour chaque troncon.
    #     factor_buff : le facteur à appliquer à la valeur de buffer
    #     resolution :
    #     cap_style :
    # RETURNS:
    #     descripteur vers les polygones
    """

    gdf = gdf.copy()

    # Suppression des géométries nulles ou vides
    gdf = gdf[
        gdf.geometry.notna() &
        ~gdf.geometry.is_empty
    ].copy()

    if gdf.empty:
        return gpd.GeoDataFrame(
            geometry=[],
            crs=gdf.crs
        )

    # Suppression de la dimension Z
    gdf["geometry"] = gdf.geometry.apply(
        lambda geom: shapely.force_2d(geom)
        if geom is not None and geom.has_z
        else geom
    )

    # Calcul de la distance de buffer
    if buffer_distance is None and field_buff != "":
        gdf["__buffer__"] = gdf[field_buff] * factor_buff

    elif buffer_distance != 0:
        gdf["__buffer__"] = buffer_distance * factor_buff

    else:
        return gdf

    # Buffer individuel de chaque tronçon
    gdf["geometry"] = gdf.apply(
        lambda row: row.geometry.buffer(
            row["__buffer__"],
            resolution=resolution,
            cap_style=cap_style
        ),
        axis=1
    )

    # Supprimer la colonne temporaire
    gdf = gdf.drop(columns=["__buffer__"])

    # Ne conserver que les géométries polygonales
    gdf["geometry"] = gdf.geometry.apply(
        lambda geom: unary_union(geom)
        if geom is not None and not geom.is_empty
        else geom
    )

    return gdf

########################################################################
# FUNCTION extract_polygons()                                          #
########################################################################
def extract_polygons(geom):
    """
    # Role : extraction polygones simples
    """
    polygons = []

    if geom is None:
        return polygons

    if geom.is_empty:
        return polygons

    if geom.geom_type == "Polygon":
        polygons.append(geom)

    elif geom.geom_type == "MultiPolygon":
        polygons.extend(list(geom.geoms))

    elif geom.geom_type == "GeometryCollection":

        for g in geom.geoms:

            if g.geom_type == "Polygon":
                polygons.append(g)

            elif g.geom_type == "MultiPolygon":
                polygons.extend(list(g.geoms))

    return polygons

########################################################################
# FUNCTION clean_gdf()                                                 #
########################################################################
def clean_gdf(gdf):
    """
    # Role : nettoyage GeoDataFrame
    """
    # supprimer géométries nulles
    gdf = gdf[gdf.geometry.notnull()]

    # supprimer géométries vides
    gdf = gdf[~gdf.geometry.is_empty]

    # réparer géométries invalides
    gdf["geometry"] = gdf.geometry.apply(make_valid)

    # garder uniquement Polygon/MultiPolygon
    gdf = gdf[
        gdf.geometry.geom_type.isin([
            "Polygon",
            "MultiPolygon"
        ])
    ]

    # supprimer surfaces nulles
    gdf = gdf[gdf.geometry.area > 0]

    return gdf

########################################################################
# FUNCTION cutPolygonSymetricDifference()                              #
########################################################################
def cutPolygonSymetricDifference(vector_input_1,
                                 vector_input_2,
                                 vector_output,
                                 format_vector='ESRI Shapefile'):
    """
    # Rôle : Réalise une différence symétrique entre deux couches polygonales.
    #
    # Résultat :
    #   (A - B) U (B - A)
    #
    # Le fichier résultat contient uniquement des polygones simples.
    #
    # Paramètres :
    #   vector_input_1 : premier fichier vecteur
    #   vector_input_2 : second fichier vecteur
    #   vector_output  : fichier vecteur de sortie
    #   format_vector  : format du fichier de sortie
    """

    # Lecture des fichiers
    ########################
    gdf1 = gpd.read_file(vector_input_1)
    gdf2 = gpd.read_file(vector_input_2)

    # Nettoyage
    #############
    gdf1 = clean_gdf(gdf1)
    gdf2 = clean_gdf(gdf2)

    # Vérification CRS
    ####################
    if gdf1.crs != gdf2.crs:
        gdf2 = gdf2.to_crs(gdf1.crs)

    # Union des géométries
    ########################
    geom1 = unary_union(gdf1.geometry)
    geom2 = unary_union(gdf2.geometry)

    # Différence symétrique
    #########################
    geom_diff = geom1.symmetric_difference(geom2)

    # Extraction polygones simples
    ################################
    polygons = extract_polygons(geom_diff)

    # Création GeoDataFrame
    #########################
    gdf_out = gpd.GeoDataFrame(
        geometry=polygons,
        crs=gdf1.crs
    )

    # Nettoyage final
    ###################
    gdf_out = gdf_out[gdf_out.geometry.notnull()]
    gdf_out = gdf_out[~gdf_out.geometry.is_empty]
    gdf_out = gdf_out[gdf_out.geometry.area > 0]

    # explode sécurité
    gdf_out = gdf_out.explode(index_parts=False)

    # reset index
    gdf_out.reset_index(drop=True, inplace=True)

    # Sauvegarde
    ##############
    if len(gdf_out) > 0:
        gdf_out.to_file(vector_output, driver=format_vector)

    else:
        print(cyan + "cutPolygonSymetricDifference() : " + bold + yelow + "Aucun polygone résultat." + endC)
    return gdf_out


#########################################################################
# FONCTION cutPolygonDifference()                                       #
#########################################################################
def cutPolygonDifference(vector_input_1,
                         vector_input_2,
                         vector_output,
                         format_vector='ESRI Shapefile'):
    """
    # Rôle :
    #   Réalise une différence asymétrique entre deux couches polygonales.
    #
    # Résultat :
    #   (A - B)
    #
    #   -> conserve uniquement les polygones du fichier 1
    #      qui ne sont pas dans le fichier 2.
    #
    # Le fichier résultat contient uniquement des polygones simples.
    #
    # Paramètres :
    #   vector_input_1 : premier fichier vecteur (A)
    #   vector_input_2 : second fichier vecteur (B)
    #   vector_output  : fichier vecteur de sortie
    #   format_vector  : format du fichier de sortie
    """

    # Lecture des fichiers
    #######################
    gdf1 = gpd.read_file(vector_input_1)
    gdf2 = gpd.read_file(vector_input_2)

    # Nettoyage
    ############
    gdf1 = clean_gdf(gdf1)
    gdf2 = clean_gdf(gdf2)

    # Vérification CRS
    ###################
    if gdf1.crs != gdf2.crs:
        gdf2 = gdf2.to_crs(gdf1.crs)

    # Union des géométries
    #######################
    geom1 = unary_union(gdf1.geometry)
    geom2 = unary_union(gdf2.geometry)

    # Différence asymétrique
    #########################
    geom_diff = geom1.difference(geom2)

    # Extraction polygones simples
    ###############################
    polygons = extract_polygons(geom_diff)

    # Création GeoDataFrame
    ########################
    gdf_out = gpd.GeoDataFrame(
        geometry=polygons,
        crs=gdf1.crs
    )

    # Nettoyage final
    ##################
    gdf_out = gdf_out[gdf_out.geometry.notnull()]
    gdf_out = gdf_out[~gdf_out.geometry.is_empty]
    gdf_out = gdf_out[gdf_out.geometry.area > 0]

    # explode sécurité
    gdf_out = gdf_out.explode(index_parts=False)

    # reset index
    gdf_out.reset_index(drop=True, inplace=True)

    # Sauvegarde
    #############
    if len(gdf_out) > 0:
        gdf_out.to_file(vector_output, driver=format_vector)

    else:
        print(cyan + "cutPolygonDifference() : " + bold + yelow + "Aucun polygone résultat." + endC)
    return gdf_out


#########################################################################
# FONCTION cutPolygonIntersection()                                     #
#########################################################################
def cutPolygonIntersection(vector_input_1,
                           vector_input_2,
                           vector_output,
                           format_vector='ESRI Shapefile'):
    """
    # Rôle :
    #   Réalise l'intersection entre deux couches polygonales.
    #
    # Résultat :
    #   (A ∩ B)
    #
    #   -> conserve uniquement les polygones présents
    #      à la fois dans le fichier 1 et le fichier 2.
    #
    # Le fichier résultat contient uniquement des polygones simples.
    #
    # Paramètres :
    #   vector_input_1 : premier fichier vecteur (A)
    #   vector_input_2 : second fichier vecteur (B)
    #   vector_output  : fichier vecteur de sortie
    #   format_vector  : format du fichier de sortie
    """

    # Lecture des fichiers
    ########################
    gdf1 = gpd.read_file(vector_input_1)
    gdf2 = gpd.read_file(vector_input_2)

    # Nettoyage
    ############
    gdf1 = clean_gdf(gdf1)
    gdf2 = clean_gdf(gdf2)

    # Vérification CRS
    ###################
    if gdf1.crs != gdf2.crs:
        gdf2 = gdf2.to_crs(gdf1.crs)

    # Union des géométries
    #######################
    geom1 = unary_union(gdf1.geometry)
    geom2 = unary_union(gdf2.geometry)

    # Intersection
    ###############
    geom_intersection = geom1.intersection(geom2)
    # Extraction polygones simples
    ###############################
    polygons = extract_polygons(geom_intersection)

    # Création GeoDataFrame
    ########################
    gdf_out = gpd.GeoDataFrame(
        geometry=polygons,
        crs=gdf1.crs
    )

    # Nettoyage final
    #################
    gdf_out = gdf_out[gdf_out.geometry.notnull()]
    gdf_out = gdf_out[~gdf_out.geometry.is_empty]
    gdf_out = gdf_out[gdf_out.geometry.area > 0]

    # explode sécurité
    gdf_out = gdf_out.explode(index_parts=False)

    # reset index
    gdf_out.reset_index(drop=True, inplace=True)

    # Sauvegarde
    ############
    if len(gdf_out) > 0:
        gdf_out.to_file(vector_output, driver=format_vector)

    else:
        print(cyan + "cutPolygonIntersection() : " + bold + yelow + "Aucun polygone résultat." + endC)

    return gdf_out

########################################################################
# FONCTION cutShapefileByExtent()                                      #
########################################################################
def cutShapefileByExtent(emprise_vector, vector_input, vector_output, epsg=2154, format_vector='ESRI Shapefile'):
    """
    # ROLE:
    #     Cut a shapefile by the extent of another shapefile and save the result.
    #
    # PARAMETERS:
    #     emprise_vector (str): the vector file used for cutting.
    #     vector_input (str): the input vector file  to be cut.
    #     vector_output (str): the output vector file  containing the clipped features.
    #     epsg (int): EPSG code of the desired projection (default is 2154).
    #     format_vector (str): Format for the output vector file (default is 'ESRI Shapefile').
    #
    # RETURNS:
    #     None
    #
    # EXAMPLE:
    #     cut_shapefile_by_extent('input.shp', 'extent.shp', 'output.shp', 2154)
    #
    """

    crs = "EPSG:" + str(epsg)
    input_gdf = gpd.read_file(vector_input)
    extent_gdf = gpd.read_file(emprise_vector).to_crs(crs)
    extent_gdf = extent_gdf.drop(columns=extent_gdf.columns.difference(['geometry']))

    # Corriger les géométries invalides
    input_gdf['geometry'] = input_gdf['geometry'].apply(lambda geom: geom.buffer(0) if not geom.is_valid else geom)

    # Clip the input shapefile by the extent shapefile
    clipped_gdf = gpd.overlay(input_gdf, extent_gdf, how='intersection', keep_geom_type=True)

    # Save the clipped shapefile to the output file
    #clipped_gdf.to_file(vector_output, crs=crs, driver=format_vector)
    clipped_gdf = clipped_gdf.set_crs(epsg=epsg, inplace=False)
    clipped_gdf.to_file(vector_output, driver=format_vector)

    return

########################################################################
# FONCTION cutPolygonesByLines()                                       #
########################################################################
# !!! Non utilisé  ne fonctionne pas !!!
def cutPolygonesByLines(vector_lines_input, vector_poly_input, vector_poly_output, epsg, path_time_log, format_vector, save_results_intermediate=False, overwrite=True) :
    """
    # ROLE:
    #     Découper des polygones ou multi-polygones par des lignes ou multi-lignes en traitement sous postgis
    #
    # ENTREES DE LA FONCTION :
    #     vector_lines_input: le vecteur de lignes de découpe d'entrée
    #     vector_poly_input: le vecteur de polygones à découpés d'entrée
    #     vector_poly_output: le vecteur e polygones de sortie découpés
    #     epsg : EPSG code de projection
    #     path_time_log : le fichier de log de sortie
    #     format_vector : format du fichier vecteur. Optionnel, par default : 'ESRI Shapefile'
    #     save_results_intermediate : fichiers de sorties intermediaires nettoyees, par defaut = False
    #     overwrite : écrase si un fichier existant a le même nom qu'un fichier de sortie, par defaut a True
    #
    # SORTIES DE LA FONCTION :
    #     na
    #
    """
    SUFFIX_DIFF = "_diff"

    # Mise à jour du Log
    starting_event = "cutPolygonesByLines() : Cuting polygons by lines  starting : "
    timeLine(path_time_log,starting_event)

    # Transformer les fichiers d'entrées en dataframe
    gdf_roads_line_filter = gpd.read_file(vector_lines_input)
    gdf_segmentation = gpd.read_file(vector_poly_input)

    # Bufferiser les ligne pour avoir des polygones très fin
    gdf_roads_line_filter_buf = gdf_roads_line_filter.copy()
    gdf_roads_line_filter_buf['geometry'] = gdf_roads_line_filter_buf.buffer(distance=0.00001)

    # Decoupage des polygones de segmentation avec les polygones très fin (presque lignes)
    gdf_seg_diff = gpd.overlay(gdf_segmentation, gdf_roads_line_filter_buf, how='difference', keep_geom_type=True)

    # Nettoyage des ring dans les polygones
    gdf_seg_diff['geometry'] = gdf_seg_diff['geometry'].apply(removeRing)
    gdf_seg_diff_explode = gdf_seg_diff.explode(index_parts=True)
    gdf_seg_diff_explode['geometry'] = gdf_seg_diff_explode.buffer(distance=0.00002)
    #gdf_seg_diff_explode['geometry'] = gdf_seg_diff_explode['geometry'].buffer(0)
    gdf_seg_diff_explode_clean = gdf_seg_diff_explode[(gdf_seg_diff_explode["geometry"].geom_type == 'Polygon') | (gdf_seg_diff_explode["geometry"].geom_type == 'MultiPolygon')]

    # Appliquer l'opération difference pour chaque paire de polygones qui se chevauchent
    for i, polygon1 in gdf_seg_diff_explode_clean.iterrows():
        polygon1['geometry'] = polygon1['geometry'].buffer(0)
        for j, polygon2 in gdf_seg_diff_explode_clean.iterrows():
            # Vérifier si les polygones se chevauchent et ne sont pas les mêmes
            polygon2['geometry'] = polygon2['geometry'].buffer(0)
            if polygon1['geometry'].is_valid and polygon2['geometry'].is_valid :
                try :
                    if i != j and polygon1['geometry'].intersects(polygon2['geometry']):
                        # Obtenir la différence entre les polygones
                        difference_geometry = polygon1['geometry'].difference(polygon2['geometry'])
                        # Mettre à jour la géométrie du polygone d'origine
                        gdf_seg_diff_explode_clean.at[i, 'geometry'] = difference_geometry
                except Exception:
                    pass # Pass car TopologyException : This can occur if the input geometry is invalid.

    # Filtrer les geometries non-polygons
    gdf_seg_diff_explode_clean = gdf_seg_diff_explode_clean[gdf_seg_diff_explode_clean['geometry'].apply(lambda geom: geom.geom_type in ['Polygon','MultiPolygon'])]

    # Sauvegarde vecteur polygones découpé
    vector_seg_diff_explode_tmp = os.path.splitext(vector_poly_output)[0] + SUFFIX_DIFF + os.path.splitext(vector_poly_output)[1]
    #gdf_seg_diff_explode_clean.to_file(vector_seg_diff_explode_tmp, driver=format_vector, crs="EPSG:" + str(epsg))
    gdf_seg_diff_explode_clean = gdf_seg_diff_explode_clean.set_crs(epsg=epsg, inplace=False)
    gdf_seg_diff_explode_clean.to_file(vector_seg_diff_explode_tmp, driver=format_vector)

    deleteFieldsVector(vector_seg_diff_explode_tmp, vector_poly_output, ['level_0', 'level_1'], format_vector)
    if os.path.isfile(vector_seg_diff_explode_tmp):
        removeVectorFile(vector_seg_diff_explode_tmp, format_vector)
    if debug >= 1:
        print(cyan + "cutPolygonesByLines() : " + endC + "Découpage des polygones par les lignes fichier de sortie :", vector_poly_output)

    # Mise à jour du Log
    ending_event = "cutPolygonesByLines() : Cuting polygons by lines ending : "
    timeLine(path_time_log,ending_event)

    return

###########################################################################################################################################
# FUNCTION  findBestNeighborsBulk()  (remplace les appels un par un à findAdjacentPolygons)                                               #
###########################################################################################################################################
def findBestNeighborsBulk(gdf, small_fids, fid_column, org_id_list_column, buffer_tolerance):
    """
    # ROLE:
    #   Équivalent vectorisé de "pour chaque petit polygone, findAdjacentPolygons(...)[0]" (le
    #   meilleur voisin = plus grande aire d'intersection), mais en UNE seule requête spatiale en
    #   bloc pour tous les petits polygones de la vague, au lieu d'un appel Python + une requête
    #   spatiale par petit polygone. Les aires d'intersection sont calculées avec les fonctions
    #   tableau de Shapely 2.0 (shapely.intersection/area sur des ndarray de géométries), qui
    #   opèrent en code compilé sur tout le tableau d'un coup au lieu d'une boucle Python.
    #
    # PARAMETERS:
    #     gdf : dataframe complet des polygones (indexé par fid_column)
    #     small_fids : liste des fid des petits polygones de la vague courante
    #     fid_column, org_id_list_column : mêmes conventions que findAdjacentPolygons()
    #     buffer_tolerance : tolérance de tampon pour la recherche d'adjacence
    # RETURNS:
    #     dict {fid_petit_polygone: fid_meilleur_voisin} (uniquement pour ceux qui ont un voisin)
    """
    small_sub = gdf.loc[small_fids]
    buffered = small_sub.geometry.buffer(buffer_tolerance).to_numpy()

    # Requête spatiale en bloc : pour tout le tableau "buffered" d'un coup, quelles lignes de gdf
    # (positions, pas labels) intersectent chaque géométrie ? Résultat : deux tableaux parallèles
    # (position dans "buffered", position dans gdf).
    input_pos, tree_pos = gdf.sindex.query(buffered, predicate="intersects")
    if len(input_pos) == 0:
        return {}

    all_geoms = gdf.geometry.to_numpy()
    all_fids = gdf[fid_column].to_numpy()
    all_org_ids = gdf[org_id_list_column].to_numpy()
    small_fids_arr = small_sub[fid_column].to_numpy()
    small_org_ids_arr = small_sub[org_id_list_column].to_numpy()

    src_fid = small_fids_arr[input_pos]
    tgt_fid = all_fids[tree_pos]
    src_org = small_org_ids_arr[input_pos]
    tgt_org = all_org_ids[tree_pos]
    src_geom = buffered[input_pos]
    tgt_geom = all_geoms[tree_pos]

    # 1er filtre, vectorisé : on écarte soi-même
    keep = (src_fid != tgt_fid)
    if not keep.any():
        return {}

    src_fid, tgt_fid = src_fid[keep], tgt_fid[keep]
    src_org, tgt_org = src_org[keep], tgt_org[keep]
    src_geom, tgt_geom = src_geom[keep], tgt_geom[keep]

    # 2e filtre : org_id disjoints (listes Python, pas vectorisable nativement -> boucle, mais
    # UNIQUEMENT sur les paires déjà réduites par la requête spatiale, donc un ensemble bien plus
    # petit que "un appel par petit polygone")
    disjoint = np.fromiter((set(a).isdisjoint(b) for a, b in zip(src_org, tgt_org)), dtype=bool, count=len(src_org))
    if not disjoint.any():
        return {}

    src_fid, tgt_fid = src_fid[disjoint], tgt_fid[disjoint]
    src_geom, tgt_geom = src_geom[disjoint], tgt_geom[disjoint]

    # Aires d'intersection calculées en bloc (vectorisé Shapely 2.0), pas paire par paire
    inter_geoms = shapely.intersection(src_geom, tgt_geom)
    inter_areas = shapely.area(inter_geoms)

    valid = inter_areas > 0.00001
    if not valid.any():
        return {}

    df_pairs = pd.DataFrame({"src": src_fid[valid], "tgt": tgt_fid[valid], "area": inter_areas[valid]})
    # Pour chaque petit polygone source, ne garder que le voisin avec la plus grande aire d'intersection
    best = df_pairs.sort_values("area", ascending=False).drop_duplicates(subset="src", keep="first")

    return dict(zip(best["src"], best["tgt"]))

###########################################################################################################################################
# FUNCTION mergeSmallPolygons()                                                                                                           #
###########################################################################################################################################
def mergeSmallPolygons(gdf, threshold_small_area_poly=1000, fid_column='FID', org_id_list_column='org_id_l', area_column='area', clean_ring=True, buffer_tolerance=0.001, debug=3):
    """
    # ROLE:
    #   Merging des petits polygones à partir de seuils sur la surface du polygone. Même comportement
    #   que la version par vagues précédente, mais avec deux optimisations supplémentaires :
    #     1. gdf est indexé par fid_column pour toute la durée du traitement -> accès O(1) au lieu
    #        de scans O(n) (gdf.loc[gdf[fid_column]==fid]) à chaque lecture/écriture de ligne.
    #     2. La recherche du meilleur voisin de CHAQUE petit polygone de la vague se fait en UNE
    #        seule requête spatiale en bloc (findBestNeighborsBulk), au lieu d'un appel Python à
    #        findAdjacentPolygons() par petit polygone. C'est ce coût d'appel répété qui dominait
    #        sur de très gros volumes (des centaines de milliers de polygones issus d'une
    #        vectorisation raster, par exemple) -> gain le plus important sur ce type de cas.
    #
    # PARAMETERS:
    #     gdf : dataframe des polygones à fusionnés d'entrée.
    #     threshold_small_area_poly : seuil des surfaces des petits polgones (default : THRESHOLD_SMALL_AREA_POLY=1000m2).
    #     fid_column : nom de la colonne contenant l'identifant du polygones (default : 'FID').
    #     org_id_list_column : nom de a colonne contenant la liste des valeur d'id d'origine (default : 'org_id_l').
    #     area_column : nom de la colonne contenant la valeur de la surface du polygones (default : 'area').
    #     clean_ring : nettoyage des anneaux sur les polygones (default : True).
    #     buffer_tolerance : tolérance de tampon pour la recherche d'adjacence (default : BUFF_TOLERANCE_SUPERPOSITION=0.001).
    #     debug : niveau de trace de debug (par défaut : 3).
    # RETURNS:
    #     dataframe des petits polygones mergés (index par défaut 0..n-1, comme la version d'origine).
    """
    gdf = gdf.copy()
    gdf['geometry'] = gdf['geometry'].buffer(0)

    if debug >= 1:
        gdf_small_area_ini = gdf[gdf[area_column] < threshold_small_area_poly]
        print(cyan + "mergeSmallPolygons() : " + endC + "length small polygon list:", len(gdf_small_area_ini))
        print(cyan + "mergeSmallPolygons() : " + endC + "length polygons list:", len(gdf))

    # Index par fid : accès O(1) (gdf.loc[[fid]], gdf.at[fid, col]) au lieu de scans O(n)
    gdf = gdf.set_index(fid_column, drop=False)

    wave = 0
    while True:
        gdf_small_area = gdf[gdf[area_column] < threshold_small_area_poly]
        if gdf_small_area.empty:
            break
        wave += 1
        gdf_small_area = gdf_small_area.sort_values(by=area_column, ascending=True)
        l_small_poly = gdf_small_area[fid_column].tolist()

        if debug >= 2:
            print(cyan + "mergeSmallPolygons() : " + endC + "vague %d : %d petits polygones à traiter sur %d au total" % (wave, len(l_small_poly), len(gdf)))

        # 1# Recherche du meilleur voisin de TOUS les petits polygones de la vague en une seule
        #    requête spatiale en bloc (remplace la boucle d'appels à findAdjacentPolygons())
        best_target = findBestNeighborsBulk(gdf, l_small_poly, fid_column, org_id_list_column, buffer_tolerance)

        if debug >= 2:
            nb_no_neighbor = len(l_small_poly) - len(best_target)
            if nb_no_neighbor > 0:
                print(cyan + "mergeSmallPolygons() : " + endC + "%d petit(s) polygone(s) sans voisin cette vague" % nb_no_neighbor)

        if not best_target:
            if debug >= 1:
                print(cyan + "mergeSmallPolygons() : " + endC + "plus aucun petit polygone n'a de voisin -> arrêt")
            break

        # 2# Résolution des conflits : une seule fusion par cible dans cette vague ; une cible qui est
        #    elle-même un petit polygone déjà pris comme source dans la même vague est ignorée (traitée
        #    à la vague suivante), pour ne jamais fusionner deux fois la même géométrie dans un même passage
        target_to_smalls = {}
        for s, t in best_target.items():
            target_to_smalls.setdefault(t, []).append(s)

        used = set()
        merges_this_wave = []
        for t, smalls in target_to_smalls.items():
            if t in used:
                continue
            smalls = [s for s in smalls if s not in used]
            if not smalls:
                continue
            merges_this_wave.append((t, smalls))
            used.add(t)
            used.update(smalls)

        # 3# Application des fusions de la vague
        to_drop_fid = []
        for t, smalls in merges_this_wave:
            if t not in gdf.index:
                continue
            row_t = gdf.loc[[t]]
            geom_merged = row_t["geometry"].values[0]
            new_area = row_t[area_column].values[0]
            new_org_id_list = list(row_t[org_id_list_column].values[0])

            for s in smalls:
                if s not in gdf.index:
                    continue
                row_s = gdf.loc[[s]]
                geom_merged = geom_merged.union(row_s["geometry"].values[0])
                new_area += row_s[area_column].values[0]
                new_org_id_list += list(row_s[org_id_list_column].values[0])

            if clean_ring:
                geom_merged = removeRing(geom_merged)

            # Fusionner les multi-polygons (ne marche pas!!) -> même garde-fou que l'original
            if geom_merged.geom_type not in ('Polygon', 'MultiPolygon'):
                if debug >= 1:
                    print(cyan + "mergeSmallPolygons() : " + endC + "fid: %s, EMPTY_CASE" % (t))
                continue

            new_org_id_list = list(set(new_org_id_list))

            gdf.at[t, "geometry"] = geom_merged
            gdf.at[t, area_column] = new_area
            gdf.at[t, org_id_list_column] = new_org_id_list

            to_drop_fid.extend(smalls)

        if to_drop_fid:
            gdf = gdf.drop(index=to_drop_fid)
        # Plus besoin de reset_index ici : l'index (le fid) reste stable d'une vague à l'autre.

        # NB : un polygone fusionné qui resterait sous le seuil sera repris automatiquement à la
        # prochaine vague (gdf_small_area est recalculé en tout début de boucle), pas besoin de le
        # ré-ajouter manuellement comme dans la version séquentielle d'origine.

    gdf = gdf.reset_index(drop=True)

    if debug >= 1:
        print(cyan + "mergeSmallPolygons() : " + endC + "Fin des traitements des petits polygones nouveaux polygons list:", len(gdf))

    return gdf

########################################################################
# FONCTION simplifyVector()                                            #
########################################################################
def simplifyVector(vector_input, vector_output, tolerance, preserve_topology=True, epsg=2154, format_vector='ESRI Shapefile'):
    """
    # ROLE:
    #     Simplify the geometries of a vector file (Douglas-Peucker algorithm) and save the result.
    #
    # PARAMETERS:
    #     vector_input (str): the input vector file to be simplified.
    #     vector_output (str): the output vector file containing the simplified features.
    #     tolerance (float): simplification level, in CRS units (meters for EPSG:2154).
    #                        The higher the value, the more simplified the geometries (0 = no change).
    #     preserve_topology (bool): if True, avoid producing invalid geometries (default is True).
    #     epsg (int): EPSG code of the desired projection (default is 2154).
    #     format_vector (str): Format (GDAL driver name) for the output vector file (default is 'ESRI Shapefile').
    #
    # RETURNS:
    #     None
    #
    # EXAMPLE:
    #     simplifyVector('input.shp', 'output.shp', 2.0, True, 2154, 'ESRI Shapefile')
    #
    """

    crs = "EPSG:" + str(epsg)
    input_gdf = gpd.read_file(vector_input)

    # Assigner ou reprojeter le système de coordonnées
    if input_gdf.crs is None:
        input_gdf = input_gdf.set_crs(crs)
    else:
        input_gdf = input_gdf.to_crs(crs)

    # Corriger les géométries invalides
    input_gdf['geometry'] = input_gdf['geometry'].apply(lambda geom: geom.buffer(0) if geom is not None and not geom.is_valid else geom)

    # Simplifier les géométries
    input_gdf['geometry'] = input_gdf.geometry.simplify(tolerance, preserve_topology=preserve_topology)

    # Supprimer les géométries vides ou nulles après simplification
    simplified_gdf = input_gdf[~(input_gdf.geometry.is_empty | input_gdf.geometry.isna())]

    # Sauvegarder le résultat
    simplified_gdf.to_file(vector_output, driver=format_vector)

    return
