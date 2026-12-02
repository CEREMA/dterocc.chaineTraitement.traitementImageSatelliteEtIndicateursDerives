#! /usr/bin/env python
# -*- coding: utf-8 -*-

#############################################################################################################################################
# Copyright (©) CEREMA/DTerOCC/DT/OSECC  All rights reserved.                                                                               #
#############################################################################################################################################

#############################################################################################################################################
#                                                                                                                                           #
# SCRIPT QUI CORRIGE LES FORMES DE POLYGONES PATATOIDES DE BATIS ISSUES D'UNE DETECTION OCS EN FORMES PLUS REPRESENTATIVES D'UN BATI        #
#                                                                                                                                           #
#############################################################################################################################################
"""
Nom de l'objet : BuildPolygonsCorrection.py
Description :
-------------
Objectif : Créer un fichier vecteur contenant les formes de bâiments corrigés
Rq :

Date de creation : 02/03/2026
----------
Histoire :
----------
Modifications :
    -
A Reflechir/A faire :
"""

# System
import os, sys, glob, argparse, subprocess, shutil

# Geomatique
from osgeo import ogr
import numpy as np
#import momepy
import pandas as pd
import geopandas as gpd
from geopandas import GeoDataFrame
from shapely.geometry import MultiLineString, LineString, MultiPolygon, Polygon, Point, box
from shapely.ops import unary_union, split, linemerge, polygonize
from shapely.validation import make_valid
from shapely.geometry.base import BaseGeometry

from skimage.measure import approximate_polygon
from buildingregulariser import regularize_geodataframe

# Librairies internes (lissage GRASS)
from Lib_log import timeLine
from Lib_display import bold,black,red,green,yellow,blue,magenta,cyan,endC,displayIHM
from Lib_grass import initializeGrass, smoothGeomGrass
from Lib_file import removeVectorFile
from Lib_vector2 import removeRing

# debug = 0 : affichage minimum de commentaires lors de l'execution du script
# debug = 1 : affichage intermédiaire de commentaires lors de l'execution du script
# debug = 2 : affichage supérieur de commentaires lors de l'execution du script etc...
debug = 3

###########################################################################################################################################
# FONCTION shapely_approx_polygon()                                                                                                       #
###########################################################################################################################################
def shapely_approx_polygon(geom, tolerance=2.0):
    if geom.is_empty or not geom.is_valid:
        return geom

    if isinstance(geom, Polygon):
        coords = np.array(geom.exterior.coords)
        approx_coords = approximate_polygon(coords, tolerance)
        if len(approx_coords) >= 3:
            return Polygon(approx_coords)
        else:
            return geom

    elif isinstance(geom, MultiPolygon):
        new_polys = []
        for poly in geom.geoms:
            simplified = shapely_approx_polygon(poly, tolerance)
            if simplified.is_valid and not simplified.is_empty:
                new_polys.append(simplified)
        return unary_union(new_polys)

    else:
        return geom

###########################################################################################################################################
# FONCTION clean_topology()                                                                                                               #
###########################################################################################################################################
def reconstruct_from_edges(geom):
    if geom.geom_type == "Polygon":
        exterior = geom.exterior
        return Polygon(exterior)
    return geom

def clean_topology2(geom):
    """
    Corrige la géométrie si elle est invalide
    """
    if geom is None or geom.is_empty:
        return None

    if not geom.is_valid:
        # make_valid peut transformer un polygon invalide en collection propre
        geom = make_valid(geom)

    # Réparer les doublons de bords : buffer 0 est un hack classique
    geom = geom.buffer(0)
    geom = reconstruct_from_edges(geom)

    # Retester si valide
    if geom.is_valid:
        return geom
    else:
        return None  # option : mettre à None les géométries irrécupérables

def clean_topology(geom, min_area=20):
    """
    Corrige les erreurs de topologie et supprime les trous trop petits,
    sans reboucher les grands trous (anneaux intérieurs).

    Paramètres :
        geom : shapely Polygon ou MultiPolygon
        min_area : surface minimale pour conserver un trou

    Retourne :
        shapely geometry nettoyée
    """
    if geom is None or geom.is_empty:
        return None

    # Rendre valide si besoin
    if not geom.is_valid:
        geom = make_valid(geom)

    # Utiliser .buffer(0) pour réparer les défauts simples
    geom = geom.buffer(0)

    def filter_polygon(p):
        if not isinstance(p, Polygon):
            return p

        # Supprimer les anneaux intérieurs trop petits
        exterior = p.exterior
        new_interiors = [ring for ring in p.interiors if Polygon(ring).area >= min_area]
        return Polygon(exterior, new_interiors)

    if isinstance(geom, Polygon):
        return filter_polygon(geom)
    elif isinstance(geom, MultiPolygon):
        cleaned_parts = [filter_polygon(p) for p in geom.geoms if p.area > 0]
        return MultiPolygon(cleaned_parts)
    else:
        return geom

###########################################################################################################################################
# FONCTION correctionBuildPolygons()                                                                                                      #
###########################################################################################################################################
def correctionBuildPolygons(vector_builds_zone_input, vector_roads_zone_input, vector_builds_zone_output, epsg=2154, path_time_log="", format_vector='ESRI Shapefile', extension_vector=".shp", save_results_intermediate=False, overwrite=True):
    """
    # ROLE:
    #     Correction d'un vecteur patatoidale de batis (Issus d'une OCS)
    #     En utilisant la donnée vecteur BDTopo route pour creer une donnée vecteur plus proche de la realité d'un bati
    #
    # ENTREES DE LA FONCTION :
    #     vector_builds_zone_input : Le vecteur d'entrée contenant les polygones de batis à corrigée
    #     vector_roads_zone_input : La donnée route issues de la BDTopo de l IGN
    #     vector_builds_zone_output : Le vecteur de sortie corrigé contenant les polygones bâtis rectifiés
    #     epsg : EPSG des fichiers de sortie utilisation de la valeur des fichiers d'entrée par defaut 2154
    #     path_time_log : le fichier de log de sortie
    #     format_vector : format du fichier vecteur. Optionnel, par default : 'ESRI Shapefile'
    #     extension_vector : extension du fichier vecteur de sortie, par defaut = '.shp'
    #     save_results_intermediate : fichiers de sorties intermediaires nettoyees, par defaut = False
    #     overwrite : écrase si un fichier existant a le même nom qu'un fichier de sortie, par defaut a True
    #
    # SORTIES DE LA FONCTION :
    #    Un vecteur batis rectifié
    #
    """

    if debug >= 2:
        print(bold + green + "correctionBuildPolygons() : Variables dans la fonction" + endC)
        print(cyan + "correctionBuildPolygons() : " + endC + "vector_builds_zone_input : " + str(vector_builds_zone_input) + endC)
        print(cyan + "correctionBuildPolygons() : " + endC + "vector_roads_zone_input : " + str(vector_roads_zone_input) + endC)
        print(cyan + "correctionBuildPolygons() : " + endC + "vector_builds_zone_output : " + str(vector_builds_zone_output) + endC)
        print(cyan + "correctionBuildPolygons() : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "correctionBuildPolygons() : " + endC + "format_vector : " + str(format_vector) + endC)
        print(cyan + "correctionBuildPolygons() : " + endC + "extension_vector : " + str(extension_vector) + endC)
        print(cyan + "correctionBuildPolygons() : " + endC + "save_results_intermediate : " + str(save_results_intermediate) + endC)
        print(cyan + "correctionBuildPolygons() : " + endC + "overwrite : " + str(overwrite) + endC)

    # Mise à jour du Log
    starting_event = "correctionBuildPolygons() : Correction builds starting : "
    timeLine(path_time_log,starting_event)

    # CONSTANTES
    SUFFIX_TMP = "_tmp"
    SUFFIX_SMOOTH = "_smooth"

    # Données temporaires
    repository = os.path.dirname(vector_builds_zone_output)
    base_name = os.path.splitext(os.path.basename(vector_builds_zone_output))[0]
    vector_builds_zone_smooth = repository + os.sep + base_name + SUFFIX_SMOOTH + extension_vector
    vector_builds_zone_output_tmp = repository + os.sep + base_name + SUFFIX_TMP + extension_vector

    # Lissage Chaiken
    #################
    # Initialisation de GRASS pour le lissage
    xmin, ymin, xmax, ymax = gpd.read_file(vector_builds_zone_input).total_bounds
    ##initializeGrass(work_dir=repository, xmin=xmin, xmax=xmax, ymin=ymin, ymax=ymax, pixel_size_x=1, pixel_size_y=1, epsg=epsg)
    ##smoothGeomGrass(vector_builds_zone_input, vector_builds_zone_smooth, {"method": "chaiken", "threshold": 60}, format_vector, True)

    # Lecture du fichier d'entrée
    gdf_builds = gpd.read_file(vector_builds_zone_smooth)

    # Correction des formes
    #######################
    #gdf_builds["geometry"] = momepy.orthogonalize(gdf_builds.geometry, tolerance=10)
    #gdf_builds["geometry"] = gdf_builds["geometry"].apply(lambda geom: geom.minimum_rotated_rectangle)
    #gdf_builds["geometry"] = gdf_builds["geometry"].apply(lambda g: momepy.straighten_segments(g, max_angle=15, tolerance=1.0))
    #gdf_builds["geometry"] = gdf_builds["geometry"].apply(lambda g: shapely_approx_polygon(g, tolerance=1.0))

    gdf_builds = gdf_builds[gdf_builds.geometry.type.isin(["Polygon", "MultiPolygon"])]
    gdf_builds["geometry"] = gdf_builds.geometry.apply(lambda geom: unary_union(geom) if geom.geom_type == 'MultiPolygon' else geom)
    gdf_builds['geometry'] = gdf_builds['geometry'].apply(lambda geom: removeRing(geom, area_threshold=20.0))

    # Nettoyage topologique !! a ne pas faire cela bouche complettement les rings!!!
    gdf_builds["geometry"] = gdf_builds["geometry"].apply(clean_topology)
    gdf_builds["geometry"] = gdf_builds["geometry"].apply(lambda g: clean_topology(g, min_area=20))

    # Supprimer les géométries vides ou None
    gdf_builds = gdf_builds[gdf_builds.geometry.notnull() & ~gdf_builds.geometry.is_empty]

    # Garder uniquement les polygones et multipolygones valides
    gdf_builds = gdf_builds[gdf_builds.geometry.type.isin(["Polygon", "MultiPolygon"])]

    # Découper avec les routes
    gdf_roads = gpd.read_file(vector_roads_zone_input)
    road_union = unary_union(gdf_roads.geometry)
    gdf_road_union = gpd.GeoDataFrame(geometry=[road_union], crs=gdf_roads.crs)
    gdf_road_union["id"] = gdf_road_union.index
    gdf_road_union = gdf_road_union.explode(index_parts=False).reset_index(drop=True)
    gdf_builds["id"] = gdf_builds.index
    gdf_builds = gdf_builds.explode(index_parts=False).reset_index(drop=True)
    gdf_builds = gpd.overlay(gdf_builds, gdf_road_union, how='difference', keep_geom_type=True)

    # Suppression des polygones inferieur a 5m2
    gdf_builds["area"] = gdf_builds.geometry.area
    gdf_builds = gdf_builds[gdf_builds.geometry.area > 5.0]

    # Ecriture du fichier de sorti
    gdf_builds = gdf_builds.set_crs("EPSG:" + str(epsg), allow_override=True)
    gdf_builds.to_file(vector_builds_zone_output_tmp, driver=format_vector)
    print(bold + green +  "correctionBuildPolygons() : " + endC + "Corrcection %s to %s temp " %(vector_builds_zone_input, vector_builds_zone_output_tmp) + endC)

    # Load your building footprints
    buildings = gpd.read_file(vector_builds_zone_output_tmp)

    # Regularize the building footprints
    regularized_buildings = regularize_geodataframe(buildings)

    # Save the results
    regularized_buildings = regularized_buildings.set_crs("EPSG:" + str(epsg), allow_override=True)
    regularized_buildings.to_file(vector_builds_zone_output, driver=format_vector)
    print(bold + green +  "correctionBuildPolygons() : " + endC + "Corrcection result %s completed" %(vector_builds_zone_output) + endC)

    # Suppression des fichiers intermédiaires
    if not save_results_intermediate :
        removeVectorFile(vector_builds_zone_smooth)
        removeVectorFile(vector_builds_zone_output_tmp)

    # Mise à jour du Log
    ending_event = "correctionBuildPolygons() : Correction builds ending : "
    timeLine(path_time_log,ending_event)

    return

###########################################################################################################################################
# MISE EN PLACE DU PARSER                                                                                                                 #
###########################################################################################################################################

# Code executé seulement dans le cas ou le script est lancé depuis une ligne de commande
# Il n'est pas executé lors d'un import BuildPolygonsCorrection.py
# Exemple de lancement en ligne de commande:
# python -m BuildPolygonsCorrection -i /mnt/RAM_disk/Nantes/bati_nantes_metropole_2024.shp -r /mnt/RAM_disk/Nantes/route.shp -o /mnt/RAM_disk/Nantes/bati_nantes_metropole_2024_correction8.shp
#                                  -vef 'ESRI Shapefile' -vee .shp -epsg 2154 -log /mnt/RAM_disk/fichierTestLog.txt

def main(gui=False):

    # Définition des différents paramètres du parser
    parser = argparse.ArgumentParser(formatter_class=argparse.RawTextHelpFormatter,  prog="BuildPolygonsCorrection", description="\
    Info : Correct a vector polygon build frome OCS to good forme. \n\
    Objectif : Correction des formes de polygone bâti issue de données OCS brute. \n\
    Example : python -m BuildPolygonsCorrection  \n\
                                     -i /mnt/RAM_disk/Nantes/bati_nantes_metropole_2024.shp \n\
                                     -r /mnt/RAM_disk/Nantes/route.shp \n\
                                     -o /mnt/RAM_disk/Nantes/bati_nantes_metropole_2024_correction8.shp \n\
                                     -vef 'ESRI Shapefile' \n\
                                     -vee .shp \n\
                                     -epsg 2154 \n\
                                     -log /mnt/RAM_disk/fichierTestLog.txt")

    parser.add_argument('-i','--vector_builds_zone_input',default="",help="Vector build input to correct", type=str, required=True)
    parser.add_argument('-r','--vector_roads_zone_input',default="",help="Vector road input data used", type=str, required=True)
    parser.add_argument('-o','--vector_builds_zone_output',default="",help="Vector vector_builds_zone_output output corrected.", type=str, required=True)
    parser.add_argument("-epsg",'--epsg',default=0,help="Option : Projection parameter of data if 0 used projection of raster file", type=int, required=False)
    parser.add_argument('-vef','--format_vector', default="ESRI Shapefile",help="Format of the output file.", type=str, required=False)
    parser.add_argument('-vee','--extension_vector',default=".shp",help="Option : Extension file for vector. By default : '.shp'", type=str, required=False)
    parser.add_argument('-log','--path_time_log',default="",help="Name of log", type=str, required=False)
    parser.add_argument('-sav','--save_results_inter',action='store_true',default=False,help="Save or delete intermediate result after the process. By default, False", required=False)
    parser.add_argument('-now','--overwrite',action='store_false',default=True,help="Overwrite files with same names. By default, True", required=False)
    parser.add_argument('-debug','--debug',default=3,help="Option : Value of level debug trace, default : 3 ",type=int, required=False)
    args = displayIHM(gui, parser)

    # RECUPERATION DES ARGUMENTS

    # Récupération du vecteur d'entrée
    if args.vector_builds_zone_input != None:
        vector_builds_zone_input = args.vector_builds_zone_input
        if not os.path.isfile(vector_builds_zone_input):
            raise NameError (cyan + "BuildPolygonsCorrection : " + bold + red  + "File %s not existe!" %(vector_builds_zone_input) + endC)

    # Récupération du vecteur d'entrée route additionelle
    if args.vector_roads_zone_input != None :
        vector_roads_zone_input = args.vector_roads_zone_input
        if not os.path.isfile(vector_roads_zone_input):
            raise NameError (cyan + "BuildPolygonsCorrection : " + bold + red  + "File %s not existe!" %(vector_roads_zone_input) + endC)

    # Récupération du fichier traité de sortie
    if args.vector_builds_zone_output != None:
        vector_builds_zone_output=args.vector_builds_zone_output

    # Paramettre de projection
    if args.epsg != None:
        epsg = args.epsg

    # Récupération du format du fichier de sortie
    if args.format_vector != None :
        format_vector = args.format_vector

    # Récupération de l'extension des fichiers vecteurs
    if args.extension_vector != None:
        extension_vector = args.extension_vector

    # Récupération du nom du fichier log
    if args.path_time_log != None:
        path_time_log = args.path_time_log

    # Récupération de l'option écrasement
    if args.save_results_inter != None:
        save_results_intermediate = args.save_results_inter

    if args.overwrite!= None:
        overwrite = args.overwrite

    # Récupération de l'option niveau de debug
    if args.debug!= None:
        global debug
        debug = args.debug

    if debug >= 3:
        print(bold + green + "BuildPolygonsCorrection : Variables dans le parser" + endC)
        print(cyan + "BuildPolygonsCorrection : " + endC + "vector_builds_zone_input : " + str(vector_builds_zone_input) + endC)
        print(cyan + "BuildPolygonsCorrection : " + endC + "vector_roads_zone_input : " + str(vector_roads_zone_input) + endC)
        print(cyan + "BuildPolygonsCorrection : " + endC + "vector_builds_zone_output : " + str(vector_builds_zone_output) + endC)
        print(cyan + "BuildPolygonsCorrection : " + endC + "epsg : " + str(epsg) + endC)
        print(cyan + "BuildPolygonsCorrection : " + endC + "format_vector : " + str(format_vector) + endC)
        print(cyan + "BuildPolygonsCorrection : " + endC + "extension_vector : " + str(extension_vector) + endC)
        print(cyan + "BuildPolygonsCorrection : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "BuildPolygonsCorrection : " + endC + "save_results_inter : " + str(save_results_intermediate) + endC)
        print(cyan + "BuildPolygonsCorrection : " + endC + "overwrite : " + str(overwrite) + endC)
        print(cyan + "BuildPolygonsCorrection : " + endC + "debug : " + str(debug) + endC)

    # EXECUTION DE LA FONCTION
    # Si les dossiers de sortie n'existent pas, on les crées
    repertory_output = os.path.dirname(vector_builds_zone_output)
    if not os.path.isdir(repertory_output):
        os.makedirs(repertory_output)

    # execution de la fonction pour une image
    correctionBuildPolygons(vector_builds_zone_input, vector_roads_zone_input, vector_builds_zone_output, epsg, path_time_log, format_vector, extension_vector, save_results_intermediate, overwrite)

# ================================================

if __name__ == '__main__':
  main(gui=False)
